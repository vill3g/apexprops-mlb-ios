import sqlite3

p = r"C:\Users\Vill3\Desktop\kalshi-ai-trader\backend\data\users.db"
conn = sqlite3.connect(p)
c = conn.cursor()
c.execute("PRAGMA table_info(users)")
print("Users cols:", [r[1] for r in c.fetchall()])
c.execute("SELECT id, username FROM users")
print("Users:", c.fetchall())

# Let's find where the 8 trades mentioned in the context came from!
# 1. KXETH15M-26NOV081700-00 (16:45 ET)
# 2. KXBTC15M-26NOV081700-00 (16:45 ET)
# 3. KXETH15M-26NOV081645-45 (16:32 ET)
# 4. KXBTC15M-26NOV081645-45 (16:32 ET)
# 5. KXSOL15M-26NOV081645-45 (16:31 ET)
# 6. KXSOL15M-26NOV081630-30 (16:15 ET)
# 7. KXETH15M-26NOV081630-30 (16:15 ET)
# 8. KXBTC15M-26NOV081630-30 (16:15 ET)

# Search all tables in users.db and trades.db for ticker KXBTC15M-26NOV081700-00 or KXETH15M-26NOV081700-00
for db_name in [r"C:\Users\Vill3\Desktop\kalshi-ai-trader\backend\data\users.db", r"C:\Users\Vill3\Desktop\kalshi-ai-trader\backend\data\trades.db"]:
    conn2 = sqlite3.connect(db_name)
    c2 = conn2.cursor()
    c2.execute("SELECT name FROM sqlite_master WHERE type='table'")
    for tbl in [r[0] for r in c2.fetchall()]:
        try:
            c2.execute(f"SELECT COUNT(*) FROM {tbl} WHERE ticker LIKE '%26NOV081700%'")
            cnt = c2.fetchone()[0]
            if cnt > 0:
                print(f"FOUND IN {db_name} -> {tbl}: {cnt} rows")
        except:
            pass
