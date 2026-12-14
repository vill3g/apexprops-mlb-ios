import os

os.chdir(r"C:\Users\Vill3\Desktop\kalshi-ai-trader")

matches = []
for root, dirs, files in os.walk("."):
    if any(p in root for p in [".git", "__pycache__", "venv", "node_modules", ".idea", "brain"]):
        continue
    for file in files:
        if file.endswith((".py", ".html", ".js")):
            path = os.path.join(root, file)
            try:
                with open(path, "r", encoding="utf-8", errors="ignore") as src:
                    content = src.read()
                    if "KXETH" in content or '"ETH"' in content or "'ETH'" in content:
                        matches.append(path)
            except Exception:
                pass

print(f"Total matches: {len(matches)}")
for m in sorted(matches):
    print(m)
