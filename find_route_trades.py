import sys, os

routes_dir = r'C:\Users\Vill3\Desktop\kalshi-ai-trader\backend\routes'
for f in os.listdir(routes_dir):
    if f.endswith('.py'):
        path = os.path.join(routes_dir, f)
        with open(path, 'r', encoding='utf-8', errors='ignore') as fl:
            content = fl.read()
            if 'recent_trades' in content or 'open_positions' in content or 'active_positions' in content or 'potential_payout' in content:
                print(f"File {f} matches:")
                for idx, line in enumerate(content.splitlines()):
                    if any(k in line for k in ['recent_trades', 'potential_payout', 'actual_payout', 'pnl_dollars', 'live_pnl']):
                        if len(line.strip()) < 120:
                            print(f"  L{idx+1}: {line.strip()[:100]}")
