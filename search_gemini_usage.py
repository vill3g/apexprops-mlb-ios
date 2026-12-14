import glob, os, re

files = glob.glob('C:/Users/Vill3/Desktop/kalshi-ai-trader/backend/**/*.py', recursive=True)
print(f"Scanning {len(files)} python files in backend...")

matches = []
for f in files:
    try:
        with open(f, 'r', encoding='utf-8', errors='ignore') as fp:
            content = fp.read()
            if 'gemini' in content.lower() or 'google.generativeai' in content.lower():
                # find lines
                for idx, line in enumerate(content.splitlines()):
                    if 'gemini' in line.lower() or 'google.generativeai' in line.lower():
                        matches.append((f, idx+1, line.strip()))
    except Exception as e:
        pass

print(f"Found {len(matches)} matches:")
for f, lno, line in matches[:35]:
    rel_f = os.path.relpath(f, 'C:/Users/Vill3/Desktop/kalshi-ai-trader')
    print(f"  {rel_f}:{lno} -> {line[:100]}")
