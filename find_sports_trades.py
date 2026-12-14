import sys, os

for root, dirs, files in os.walk(r'C:\Users\Vill3\Desktop\kalshi-ai-trader'):
    if any(ig in root for ig in ['.git', 'node_modules', '__pycache__']):
        continue
    for f in files:
        if f.endswith('.py') or f.endswith('.html') or f.endswith('.js'):
            p = os.path.join(root, f)
            with open(p, 'r', encoding='utf-8', errors='ignore') as fl:
                c = fl.read()
                if 'sports_trades' in c.lower() or 'sportstrades' in c.lower():
                    for idx, line in enumerate(c.splitlines()):
                        if 'sports_trades' in line.lower() or 'sportstrades' in line.lower():
                            if len(line.strip()) < 120:
                                print(f"{os.path.relpath(p, r'C:\Users\Vill3\Desktop\kalshi-ai-trader')}:{idx+1}: {line.strip()[:100]}")
