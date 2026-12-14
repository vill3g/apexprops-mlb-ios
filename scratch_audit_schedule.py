html_path = r'C:\Users\Vill3\Desktop\kalshi-ai-trader\static\saas_dashboard.html'
with open(html_path, 'r', encoding='utf-8') as f:
    lines = f.readlines()

for i, l in enumerate(lines[39270:39380]):
    print(f"{i+39271:5d}: {l.rstrip()}")
