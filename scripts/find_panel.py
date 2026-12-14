with open(r'C:\Users\Vill3\Desktop\kalshi-ai-trader\static\saas_dashboard.html', 'r', encoding='utf-8') as f:
    text = f.read()

import re
matches = list(re.finditer(r'<[a-z0-9]+[^>]+id=["\']recent-executions-panel', text, re.I))
print(f"Matches count: {len(matches)}")
for m in matches:
    pos = m.start()
    line_no = text[:pos].count('\n') + 1
    print(f"Line {line_no}: {text[pos:pos+200]}")
