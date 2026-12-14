import sqlite3

conn = sqlite3.connect(r'C:\Users\Vill3\Desktop\kalshi-ai-trader\backend\data\sports_ladder.db')
c = conn.cursor()
c.execute("SELECT * FROM sports_ladder_steps ORDER BY step_id DESC LIMIT 5")
cols = [col[0] for col in c.description]
rows = c.fetchall()
print(f"Total steps: {len(rows)}")
for r in rows:
    d = dict(zip(cols, r))
    print("Step:", d)

print("\n--- sports_daily_singles ---")
c.execute("SELECT * FROM sports_daily_singles ORDER BY id DESC LIMIT 5")
cols2 = [col[0] for col in c.description]
rows2 = c.fetchall()
for r in rows2:
    print(dict(zip(cols2, r)))

print("\n--- shadow_income_allocations ---")
c.execute("SELECT * FROM shadow_income_allocations ORDER BY id DESC LIMIT 5")
cols3 = [col[0] for col in c.description]
rows3 = c.fetchall()
for r in rows3:
    print(dict(zip(cols3, r)))

conn.close()
