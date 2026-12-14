import json
from datetime import datetime

with open('C:/Users/Vill3/Desktop/kalshi-ai-trader/backend/data/gemini_latest_decisions.json', 'r') as f:
    data = json.load(f)
    btc = data.get('BTC', {})
    council = btc.get('council', {})
    print("Council info:")
    for k, v in council.items():
        print(f"  {k}: {str(v)[:140]}")
