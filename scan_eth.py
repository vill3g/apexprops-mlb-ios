
import os, re

matches = []
for root, dirs, files in os.walk('.'):
    if any(p in root for p in ['.git', '__pycache__', 'venv', 'node_modules', '.idea']):
        continue
    for file in files:
        if file.endswith(('.py', '.html', '.js', '.json')):
            path = os.path.join(root, file)
            try:
                with open(path, 'r', encoding='utf-8', errors='ignore') as src:
                    content = src.read()
                    if 'ETH' in content or 'KXETH' in content or 'ethereum' in content.lower():
                        matches.append(path)
            except Exception:
                pass

print(f'Total files mentioning ETH: {len(matches)}')
for m in sorted(matches)[:35]:
    print(m)
