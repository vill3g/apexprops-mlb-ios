path = r'C:\Users\Vill3\Desktop\kalshi-ai-trader\backend\auth\routes.py'
with open(path, 'r', encoding='utf-8') as f:
    text = f.read()

lines = text.splitlines()
for i, l in enumerate(lines):
    if 'get_recent_trades' in l or 'get_recent_sports_trades' in l:
        print(f"L{i+1}: {l.strip()[:100]}")
        for j in range(i+1, min(len(lines), i+25)):
            print(f"  L{j+1}: {lines[j].strip()[:100]}")
