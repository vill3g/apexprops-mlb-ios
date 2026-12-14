import sys, os

for root, dirs, files in os.walk(r'C:\Users\Vill3\Desktop\kalshi-ai-trader\backend'):
    for f in files:
        if f.endswith('.py'):
            p = os.path.join(root, f)
            with open(p, 'r', encoding='utf-8', errors='ignore') as fl:
                c = fl.read()
                if 'get_open_trades' in c or 'get_recent_trades' in c or 'open_positions' in c:
                    for idx, line in enumerate(c.splitlines()):
                        if 'pnl' in line.lower() and ('open' in line.lower() or 'payout' in line.lower() or 'potential' in line.lower() or 'wager' in line.lower()):
                            if len(line.strip()) < 140:
                                print(f"{f}:{idx+1}: {line.strip()}")
