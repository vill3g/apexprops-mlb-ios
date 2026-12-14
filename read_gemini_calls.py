with open('C:/Users/Vill3/Desktop/kalshi-ai-trader/backend/data/gemini_calls.json', 'r') as f:
    text = f.read()
    print("gemini_calls.json length:", len(text))
    import json
    data = json.loads(text)
    print("Type of data:", type(data))
    if isinstance(data, list):
        print(f"Total calls logged: {len(data)}")
        if data:
            print("Latest call timestamp:", data[-1].get('timestamp') or data[-1].get('time'))
            print("Latest call keys:", list(data[-1].keys()))
            print("Latest call model:", data[-1].get('model'))
            print("Latest call status:", data[-1].get('status') or data[-1].get('decision'))
    elif isinstance(data, dict):
        print("Dict keys:", list(data.keys())[:10])
