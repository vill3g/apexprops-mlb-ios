import sqlite3
import json
from datetime import datetime
from zoneinfo import ZoneInfo

db_path = r"C:\Users\Vill3\Desktop\kalshi-ai-trader\backend\data\sports_ladder.db"
conn = sqlite3.connect(db_path)
cur = conn.cursor()

# 1. Deactivate STANDARD challenges for user 7
cur.execute("UPDATE sports_ladder_challenge SET status = 'PAUSED', is_enabled = 0 WHERE user_id = 7 AND ladder_type = 'STANDARD'")

# 2. Activate ROLLOVER_90 challenge lad_1795725299_cf555e
cid = "lad_1795725299_cf555e"
cur.execute("""
    UPDATE sports_ladder_challenge 
    SET status = 'ACTIVE', is_enabled = 1, current_step = 1, starting_stake = 5.0, current_bankroll = 5.0, updated_at = ?
    WHERE challenge_id = ?
""", (datetime.now(ZoneInfo("America/New_York")).isoformat(), cid))

# 3. Construct Step 1 legs (Late Afternoon Window)
s1_legs = [
    {
        "ticker": "KXNFLTOTAL-26NOV26PHIDAL-30",
        "event_ticker": "KXNFLTOTAL-26NOV26PHIDAL",
        "series_ticker": "KXNFLTOTAL",
        "sport": "NFL",
        "matchup": "Philadelphia Eagles @ Dallas Cowboys",
        "title": "Philadelphia Eagles @ Dallas Cowboys",
        "team": "Over 29.5 points scored",
        "line": "Over 29.5 points scored",
        "strike_details": "Over 29.5 points scored",
        "side": "YES",
        "price": 0.95,
        "odds_pct": 95,
        "start_time": "2026-11-26T16:30:00-05:00",
        "start_time_iso": "2026-11-26T16:30:00-05:00",
        "close_time": "2026-11-28T21:30:00Z",
        "expected_expiration_time": "2026-11-28T21:30:00Z",
        "custom_override": True,
        "step_locked": True,
        "game_key": "26NOV26PHIDAL"
    },
    {
        "ticker": "KXNFLSPREAD-26NOV26PHIDAL-PHI7",
        "event_ticker": "KXNFLSPREAD-26NOV26PHIDAL",
        "series_ticker": "KXNFLSPREAD",
        "sport": "NFL",
        "matchup": "Philadelphia Eagles @ Dallas Cowboys",
        "title": "Philadelphia Eagles @ Dallas Cowboys",
        "team": "NO · Philadelphia wins by over 6.5 points",
        "line": "NO · Philadelphia wins by over 6.5 points",
        "strike_details": "NO · Philadelphia wins by over 6.5 points",
        "side": "NO",
        "price": 0.92,
        "odds_pct": 92,
        "start_time": "2026-11-26T16:30:00-05:00",
        "start_time_iso": "2026-11-26T16:30:00-05:00",
        "close_time": "2026-11-28T21:30:00Z",
        "expected_expiration_time": "2026-11-28T21:30:00Z",
        "custom_override": True,
        "step_locked": True,
        "game_key": "26NOV26PHIDAL"
    },
    {
        "ticker": "KXBRASILEIROTOTAL-26NOV26SPACR-1",
        "event_ticker": "KXBRASILEIROTOTAL-26NOV26SPACR",
        "series_ticker": "KXBRASILEIROTOTAL",
        "sport": "SOC",
        "matchup": "São Paulo vs Criciúma",
        "title": "São Paulo vs Criciúma",
        "team": "Over 0.5 goals scored",
        "line": "Over 0.5 goals scored",
        "strike_details": "Over 0.5 goals scored",
        "side": "YES",
        "price": 0.94,
        "odds_pct": 94,
        "start_time": "2026-11-26T18:00:00-05:00",
        "start_time_iso": "2026-11-26T18:00:00-05:00",
        "close_time": "2026-11-28T23:00:00Z",
        "expected_expiration_time": "2026-11-28T23:00:00Z",
        "custom_override": True,
        "step_locked": True,
        "game_key": "26NOV26SPACR"
    }
]

# Calculate S1 odds
s1_odds = 0.95 * 0.92 * 0.94
s1_wager = 5.0
s1_payout = round(s1_wager / s1_odds, 2)

# Save Step 1
cur.execute("DELETE FROM sports_ladder_steps WHERE challenge_id = ? AND step_number = 1", (cid,))
cur.execute("""
    INSERT INTO sports_ladder_steps 
    (step_id, challenge_id, step_number, status, wager, combined_odds, potential_payout, actual_payout, legs_json, start_time, created_at)
    VALUES (?, ?, 1, 'ACTIVE', ?, ?, ?, 0.0, ?, '2026-11-26T16:30:00-05:00', ?)
""", (f"{cid}_step_1", cid, s1_wager, round(s1_odds, 4), s1_payout, json.dumps(s1_legs), datetime.now(ZoneInfo("America/New_York")).isoformat()))

# 4. Construct Step 2 legs (Prime Time Evening Window)
s2_legs = [
    {
        "ticker": "KXLIGAMXTOTAL-26NOV26PACCDG-1",
        "event_ticker": "KXLIGAMXTOTAL-26NOV26PACCDG",
        "series_ticker": "KXLIGAMXTOTAL",
        "sport": "SOC",
        "matchup": "Pachuca vs Guadalajara",
        "title": "Pachuca vs Guadalajara",
        "team": "Over 0.5 goals scored",
        "line": "Over 0.5 goals scored",
        "strike_details": "Over 0.5 goals scored",
        "side": "YES",
        "price": 0.93,
        "odds_pct": 93,
        "start_time": "2026-11-26T20:00:00-05:00",
        "start_time_iso": "2026-11-26T20:00:00-05:00",
        "close_time": "2026-11-29T01:00:00Z",
        "expected_expiration_time": "2026-11-29T01:00:00Z",
        "custom_override": True,
        "step_locked": True,
        "game_key": "26NOV26PACCDG"
    },
    {
        "ticker": "KXNCAAFTOTAL-26NOV26TCUTTU-28",
        "event_ticker": "KXNCAAFTOTAL-26NOV26TCUTTU",
        "series_ticker": "KXNCAAFTOTAL",
        "sport": "NCAAF",
        "matchup": "TCU Horned Frogs @ Texas Tech Red Raiders",
        "title": "TCU Horned Frogs @ Texas Tech Red Raiders",
        "team": "Over 27.5 points scored",
        "line": "Over 27.5 points scored",
        "strike_details": "Over 27.5 points scored",
        "side": "YES",
        "price": 0.94,
        "odds_pct": 94,
        "start_time": "2026-11-26T20:00:00-05:00",
        "start_time_iso": "2026-11-26T20:00:00-05:00",
        "close_time": "2026-11-29T01:00:00Z",
        "expected_expiration_time": "2026-11-29T01:00:00Z",
        "custom_override": True,
        "step_locked": True,
        "game_key": "26NOV26TCUTTU"
    },
    {
        "ticker": "KXNCAAFSPREAD-26NOV26TCUTTU-TCU5",
        "event_ticker": "KXNCAAFSPREAD-26NOV26TCUTTU",
        "series_ticker": "KXNCAAFSPREAD",
        "sport": "NCAAF",
        "matchup": "TCU Horned Frogs @ Texas Tech Red Raiders",
        "title": "TCU Horned Frogs @ Texas Tech Red Raiders",
        "team": "NO · TCU wins by over 4.5 points",
        "line": "NO · TCU wins by over 4.5 points",
        "strike_details": "NO · TCU wins by over 4.5 points",
        "side": "NO",
        "price": 0.92,
        "odds_pct": 92,
        "start_time": "2026-11-26T20:00:00-05:00",
        "start_time_iso": "2026-11-26T20:00:00-05:00",
        "close_time": "2026-11-29T01:00:00Z",
        "expected_expiration_time": "2026-11-29T01:00:00Z",
        "custom_override": True,
        "step_locked": True,
        "game_key": "26NOV26TCUTTU"
    },
    {
        "ticker": "KXNFLTOTAL-26NOV26KCBUF-30",
        "event_ticker": "KXNFLTOTAL-26NOV26KCBUF",
        "series_ticker": "KXNFLTOTAL",
        "sport": "NFL",
        "matchup": "Kansas City Chiefs @ Buffalo Bills",
        "title": "Kansas City Chiefs @ Buffalo Bills",
        "team": "Over 29.5 points scored",
        "line": "Over 29.5 points scored",
        "strike_details": "Over 29.5 points scored",
        "side": "YES",
        "price": 0.93,
        "odds_pct": 93,
        "start_time": "2026-11-26T20:20:00-05:00",
        "start_time_iso": "2026-11-26T20:20:00-05:00",
        "close_time": "2026-11-29T01:20:00Z",
        "expected_expiration_time": "2026-11-29T01:20:00Z",
        "custom_override": True,
        "step_locked": True,
        "game_key": "26NOV26KCBUF"
    },
    {
        "ticker": "KXLIGAMXTOTAL-26NOV26LEOCRA-1",
        "event_ticker": "KXLIGAMXTOTAL-26NOV26LEOCRA",
        "series_ticker": "KXLIGAMXTOTAL",
        "sport": "SOC",
        "matchup": "Club León vs Cruz Azul",
        "title": "Club León vs Cruz Azul",
        "team": "Over 0.5 goals scored",
        "line": "Over 0.5 goals scored",
        "strike_details": "Over 0.5 goals scored",
        "side": "YES",
        "price": 0.94,
        "odds_pct": 94,
        "start_time": "2026-11-26T22:10:00-05:00",
        "start_time_iso": "2026-11-26T22:10:00-05:00",
        "close_time": "2026-11-29T03:10:00Z",
        "expected_expiration_time": "2026-11-29T03:10:00Z",
        "custom_override": True,
        "step_locked": True,
        "game_key": "26NOV26LEOCRA"
    }
]

# Calculate S2 odds
s2_odds = 0.93 * 0.94 * 0.92 * 0.93 * 0.94
s2_wager = s1_payout
s2_payout = round(s2_wager / s2_odds, 2)

# Save Step 2
cur.execute("DELETE FROM sports_ladder_steps WHERE challenge_id = ? AND step_number = 2", (cid,))
cur.execute("""
    INSERT INTO sports_ladder_steps 
    (step_id, challenge_id, step_number, status, wager, combined_odds, potential_payout, actual_payout, legs_json, start_time, created_at)
    VALUES (?, ?, 2, 'PENDING', ?, ?, ?, 0.0, ?, '2026-11-26T20:00:00-05:00', ?)
""", (f"{cid}_step_2", cid, s2_wager, round(s2_odds, 4), s2_payout, json.dumps(s2_legs), datetime.now(ZoneInfo("America/New_York")).isoformat()))

conn.commit()
conn.close()

print(f"Step 1 locked: Wager ${s1_wager} -> Payout ${s1_payout} ({len(s1_legs)} legs, odds {s1_odds:.4f})")
print(f"Step 2 locked: Wager ${s2_wager} -> Payout ${s2_payout} ({len(s2_legs)} legs, odds {s2_odds:.4f})")
