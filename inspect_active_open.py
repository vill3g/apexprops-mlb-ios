import sqlite3
import json

conn = sqlite3.connect(r'C:\Users\Vill3\Desktop\kalshi-ai-trader\backend\data\users.db')
c = conn.cursor()
c.execute("SELECT id, ticker, side, entry_price, status, raw_json FROM trades WHERE id = 'd985083e-06d6-4962-9373-3aa1066afee2'")
row = c.fetchone()
print('Trade ID:', row[0], 'Ticker:', row[1], 'Side:', row[2], 'Entry:', row[3])
rj = json.loads(row[5])
print('Strike:', rj.get('strike') or rj.get('strike_price'))
print('Direction:', rj.get('direction'))
print('Mode:', rj.get('mode'))
print('Max seen bid:', rj.get('max_seen_bid'))
print('Min seen bid:', rj.get('min_seen_bid'))
print('Bid path:', rj.get('bid_path'))
