with open('C:/Users/Vill3/Desktop/kalshi-ai-trader/backend/routes/engine_sports.py', 'r', encoding='utf-8') as f:
    for idx, line in enumerate(f, 1):
        if '/ladder/current' in line or 'LOST' in line or 'SETTLED_WIN' in line:
            print(f"L{idx}: {line.strip()[:100]}")
