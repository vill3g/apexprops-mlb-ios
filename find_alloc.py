path = r'C:\Users\Vill3\Desktop\kalshi-ai-trader\static\saas_dashboard.html'
with open(path, 'r', encoding='utf-8') as f:
    text = f.read()

lines = text.splitlines()
for i, l in enumerate(lines):
    if 'recent_allocations' in l or 'shadow_income_allocations' in l or 'recent_alloc' in l:
        print(f"L{i+1}: {l.strip()[:100]}")
