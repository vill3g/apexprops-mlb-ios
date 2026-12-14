path = r'C:\Users\Vill3\Desktop\kalshi-ai-trader\backend\routes\engine_sports.py'
with open(path, 'r', encoding='utf-8') as f:
    text = f.read()

lines = text.splitlines()
for i, l in enumerate(lines):
    if any(k in l.lower() for k in ['recent_allocations', 'recent_trades', 'sports_daily_singles', 'daily_singles', 'shadow_income_allocations', 'sports_ladder_steps']):
        print(f"L{i+1}: {l.strip()[:100]}")
