import json

file_path = 'backend/data/users/7/trades_history.json'
with open(file_path, 'r', encoding='utf-8') as f:
    data = json.load(f)

recent = data[-15:]
lines = []
for t in recent:
    ticker = t.get('ticker')
    side = t.get('side')
    ts = t.get('timestamp')
    status = t.get('status')
    pnl = t.get('pnl')
    cost = t.get('cost')
    entry = t.get('entry_price')
    exit_p = t.get('exit_price')
    exit_r = t.get('exit_reason')
    reason = str(t.get('catalysts')[:1])
    lines.append(f"{ticker} | {side} @ {entry} | {ts} | status={status} | cost={cost} | exit={exit_p} ({exit_r}) | pnl={pnl}")

with open('recent_audit.txt', 'w', encoding='utf-8') as f:
    f.write('\n'.join(lines))

print(f"Extracted {len(lines)} trades to recent_audit.txt")
