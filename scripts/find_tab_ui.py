import os
import re

root_dir = r"C:\Users\Vill3\Desktop\kalshi-ai-trader"
matches = []

for root, dirs, files in os.walk(root_dir):
    if ".venv" in root or ".git" in root or "__pycache__" in root or "backups" in root:
        continue
    for f in files:
        if f.endswith(('.html', '.js', '.css', '.py')):
            fp = os.path.join(root, f)
            try:
                with open(fp, 'r', encoding='utf-8', errors='ignore') as fl:
                    txt = fl.read()
                    if "90%+ Rollover" in txt or "Shadow Income" in txt:
                        matches.append((fp, "90%+ Rollover" in txt, "Shadow Income" in txt))
            except Exception as e:
                pass

print(f"Found {len(matches)} files:")
for m in matches:
    print(f"  {m[0]} (90%: {m[1]}, Shadow: {m[2]})")
