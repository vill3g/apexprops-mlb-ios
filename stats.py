import sqlite3

conn = sqlite3.connect('C:/Users/Vill3/Desktop/kalshi-ai-trader/backend/data/trades.db')
c = conn.cursor()
c.execute("SELECT result, count(id) FROM trades WHERE asset IN ('BTC', 'ETH') GROUP BY result")
print(c.fetchall())
