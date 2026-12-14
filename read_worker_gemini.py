with open('C:/Users/Vill3/Desktop/kalshi-ai-trader/worker.log', 'r', encoding='utf-8', errors='ignore') as f:
    lines = [l.strip() for l in f.readlines() if 'gemini' in l.lower()]
    for l in lines[-20:]:
        print(l.encode('ascii', 'ignore').decode('ascii'))
