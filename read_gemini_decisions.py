import json
from datetime import datetime

try:
    with open('C:/Users/Vill3/Desktop/kalshi-ai-trader/backend/data/gemini_latest_decisions.json', 'r') as f:
        data = json.load(f)
        print("Keys in latest decisions:", list(data.keys())[:10])
        # Look at the most recent decision
        for k in list(data.keys())[-3:]:
            entry = data[k]
            print(f"\n--- Decision for {k} ---")
            if isinstance(entry, dict):
                for subk in ['asset', 'decision', 'direction', 'confidence', 'reasoning', 'model', 'timestamp', 'strike', 'price']:
                    if subk in entry:
                        print(f"  {subk}: {str(entry[subk])[:100]}")
            else:
                print("  Val:", str(entry)[:100])
except Exception as e:
    print("Error reading decisions:", e)
