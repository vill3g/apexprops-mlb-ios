path = r'C:\Users\Vill3\Desktop\kalshi-ai-trader\static\saas_dashboard.html'
with open(path, 'r', encoding='utf-8') as f:
    text = f.read()

lines = text.splitlines()
for i, l in enumerate(lines):
    if 'renderShadowIncomeBoard' in l or 'recent_allocations' in l:
        print(f"L{i+1}: {l.strip()[:100]}")
