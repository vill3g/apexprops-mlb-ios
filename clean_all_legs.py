import sqlite3
import json
import re

db_path = r"C:\Users\Vill3\Desktop\kalshi-ai-trader\backend\data\sports_ladder.db"
conn = sqlite3.connect(db_path)
conn.row_factory = sqlite3.Row
cur = conn.cursor()

cur.execute("SELECT step_id, challenge_id, step_number, legs_json FROM sports_ladder_steps")
rows = cur.fetchall()

total_fixed = 0
for r in rows:
    if not r["legs_json"]:
        continue
    legs = json.loads(r["legs_json"])
    changed = False
    for l in legs:
        m = str(l.get("matchup") or l.get("title") or "").strip()
        t = str(l.get("team") or "").strip()
        line = str(l.get("line") or "").strip()
        tk = str(l.get("ticker") or "")
        
        # Check if t or line is matchup-like
        def is_matchup(val):
            if not val:
                return False
            val_low = val.strip().lower()
            m_low = m.strip().lower()
            if m_low and (val_low == m_low or (len(m_low) > 5 and len(val_low) > 5 and (m_low in val_low or val_low in m_low))):
                if not any(k in val_low for k in ["over", "under", "points", "goals", "spread", "+", "-"]):
                    return True
            if any(k in val_low for k in [" vs ", " @ ", " v "]):
                if not any(k in val_low for k in ["over", "under", "points", "goals", "spread", "+", "-"]):
                    return True
            return False

        if is_matchup(t) or is_matchup(line):
            # Derive clean prop
            clean_prop = None
            if "TOTAL" in tk:
                parts = tk.split("-")
                last = parts[-1]
                if last.isdigit():
                    num = float(last) - 0.5
                    unit = "goals scored" if any(x in tk for x in ["UEL", "UECL", "UCL", "EPL", "LIGA", "SERIE", "BUNDES", "MLS", "SOC", "NHL"]) else "points scored"
                    clean_prop = f"Over {num:g} {unit}"
            elif "SPREAD" in tk:
                parts = tk.split("-")
                last = parts[-1]
                m_spr = re.match(r"^([A-Z]+)(\d+)$", last)
                if m_spr:
                    num = float(m_spr.group(2)) - 0.5
                    clean_prop = f"{m_spr.group(1)} wins by over {num:g} points"

            if clean_prop:
                print(f"Fixing [{r['challenge_id']} step {r['step_number']}] {tk}: '{t}' -> '{clean_prop}'")
                l["team"] = clean_prop
                l["line"] = clean_prop
                l["strike_details"] = clean_prop
                changed = True

    if changed:
        cur.execute("UPDATE sports_ladder_steps SET legs_json = ? WHERE step_id = ?", (json.dumps(legs), r["step_id"]))
        total_fixed += 1

conn.commit()
conn.close()
print(f"Total steps updated: {total_fixed}")
