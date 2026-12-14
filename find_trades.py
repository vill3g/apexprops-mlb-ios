import sys

path = r'C:\Users\Vill3\Desktop\kalshi-ai-trader\static\saas_dashboard.html'
with open(path, 'r', encoding='utf-8') as f:
    text = f.read()

lines = text.splitlines()
for i, l in enumerate(lines):
    if 'tradescontainer' in l.lower() or 'rendertrades' in l.lower() or 'updatetrades' in l.lower():
        ascii_line = l.strip()[:100].encode('ascii', errors='replace').decode('ascii')
        print(f"L{i+1}: {ascii_line}")
