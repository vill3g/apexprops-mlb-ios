import sys, sqlite3
sys.path.append('C:/Users/Vill3/Desktop/kalshi-ai-trader')
from backend.btc.kalshi_client import KalshiClient
from backend.btc.gemini_15m_gate import get_gemini_api_key

print('=== KALSHI CLIENT CHECK ===')
try:
    kc = KalshiClient()
    bal = kc.get_balance()
    print('Kalshi Live Balance:', bal)
except Exception as e:
    print('Kalshi Client Error:', e)

print('=== GEMINI API KEY CHECK ===')
k = get_gemini_api_key()
print('Gemini Key present:', bool(k), 'Length:', len(k) if k else 0)

print('=== TRADES DB AUDIT ===')
try:
    with sqlite3.connect('C:/Users/Vill3/Desktop/kalshi-ai-trader/backend/data/trades.db') as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT name FROM sqlite_master WHERE type='table';")
        tables = [r[0] for r in cursor.fetchall()]
        print('Trades DB Tables:', tables)
        for t in tables[:8]:
            cursor.execute(f"SELECT count(*) FROM {t};")
            cnt = cursor.fetchone()[0]
            print(f"  {t}: {cnt} rows")
except Exception as e:
    print('Trades DB Error:', e)
