import os

for root, dirs, files in os.walk(r'C:\Users\Vill3\Desktop\kalshi-ai-trader'):
    if any(x in root for x in ['node_modules', '.venv', '.git', '__pycache__', 'chrome_temp']):
        continue
    for f in files:
        if f.endswith('.py'):
            p = os.path.join(root, f)
            try:
                with open(p, 'r', encoding='utf-8', errors='ignore') as fp:
                    content = fp.read()
                    if 'Oversold Bounce Mandate' in content:
                        print('FOUND IN:', p)
            except Exception as e:
                pass
print('Done search.')
