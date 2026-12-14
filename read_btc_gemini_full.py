import json

with open('C:/Users/Vill3/Desktop/kalshi-ai-trader/backend/data/gemini_latest_decisions.json', 'r') as f:
    data = json.load(f)
    print("Full BTC decision:")
    for k, v in data.get('BTC', {}).items():
        s = f"  {k}: {str(v)[:140]}"
        print(s.encode('ascii', 'ignore').decode('ascii'))
