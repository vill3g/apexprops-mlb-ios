with open(r'C:\Users\Vill3\Desktop\kalshi-ai-trader\static\saas_dashboard.html', 'r', encoding='utf-8') as f:
    lines = f.readlines()

for i, l in enumerate(lines[5605:5650]):
    clean = l.strip()[:120].encode('ascii', errors='replace').decode('ascii')
    print(f"{5606+i}: {clean}")
