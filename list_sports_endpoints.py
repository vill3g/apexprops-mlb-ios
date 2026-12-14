import re

text = open(r'C:\Users\Vill3\Desktop\kalshi-ai-trader\backend\routes\engine_sports.py', 'r', encoding='utf-8').read()
for m in re.finditer(r'@sports_router\.(get|post)\((.*?)\)\s*\n(?:async\s+)?def\s+([a-zA-Z0-9_]+)', text):
    path = m.group(2).split(',')[0].strip('\"\' ')
    if any(k in path for k in ['ladder', 'feed', 'scan', 'prop', 'opp', 'sched', 'live']):
        print(f"{m.group(1).upper():5} {path:45} -> {m.group(3)}")
