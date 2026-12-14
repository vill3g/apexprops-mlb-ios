import sys, os, sqlite3
sys.path.insert(0, os.path.abspath("C:/Users/Vill3/Desktop/kalshi-ai-trader"))
from backend.database.models import get_db_connection

# 1. Clean users.db trades
conn_u = get_db_connection()
cu = conn_u.cursor()
cu.execute("DELETE FROM trades WHERE id = '01a1b985-8610-7ae6-a857-f90de3b7e217' OR raw_json LIKE '%combo_1794113863_271f14%'")
conn_u.commit()
conn_u.close()

# 2. Clean trades.db
conn_t = sqlite3.connect('C:/Users/Vill3/Desktop/kalshi-ai-trader/backend/data/trades.db')
ct = conn_t.cursor()
ct.execute("DELETE FROM trades WHERE ticker LIKE 'KXROLLOVER90-STEP1-U%'")
conn_t.commit()
conn_t.close()
print("Cleaned stale in-play trades from both trade databases!")
